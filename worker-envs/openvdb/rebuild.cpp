// Thin native glue: OpenVDB meshing and distance reconstruction with source-sign oracle.
#include <openvdb/io/File.h>
#include <openvdb/openvdb.h>
#include <openvdb/tools/Composite.h>
#include <openvdb/tools/MeshToVolume.h>
#include <openvdb/tools/VolumeToMesh.h>

#include <cmath>
#include <iostream>
#include <stdexcept>
#include <vector>

openvdb::FloatGrid::Ptr readGrid(const char *path) {
  openvdb::io::File file(path);
  file.open();
  auto grid = openvdb::gridPtrCast<openvdb::FloatGrid>(file.readGrid("distance"));
  file.close();
  if (!grid)
    throw std::runtime_error("Expected FloatGrid");
  return grid;
}

int main(int argc, char **argv) {
  try {
    if (argc == 6 && std::string(argv[1]) == "csg") {
      openvdb::initialize();
      auto a = readGrid(argv[2]);
      auto b = readGrid(argv[3]);
      const std::string mode(argv[5]);
      if (a->transform() != b->transform())
        throw std::runtime_error("Grid transforms differ");
      if (mode == "union")
        openvdb::tools::csgUnion(*a, *b);
      else if (mode == "difference")
        openvdb::tools::csgDifference(*a, *b);
      else if (mode == "intersection")
        openvdb::tools::csgIntersection(*a, *b);
      else
        throw std::runtime_error("Unsupported CSG mode");
      a->setName("distance");
      openvdb::io::File output(argv[4]);
      output.write(openvdb::GridPtrVec{a});
      output.close();
      return 0;
    }
    if (argc != 5)
      throw std::runtime_error("Expected input, output, voxel size, half width");
    openvdb::initialize();
    openvdb::io::File input(argv[1]);
    input.open();
    auto source = openvdb::gridPtrCast<openvdb::FloatGrid>(input.readGrid("distance"));
    input.close();
    const double voxel = std::stod(argv[3]);
    const float width = std::stof(argv[4]);
    if (!source || std::abs(source->voxelSize().x() - voxel) > voxel * 1e-6)
      throw std::runtime_error("Oracle rebuild requires unchanged voxel spacing");
    openvdb::tools::VolumeToMesh mesher(0.0);
    mesher(*source);
    if (mesher.pointListSize() < 4)
      throw std::runtime_error("Empty source isosurface");
    std::vector<openvdb::Vec3s> points;
    points.reserve(mesher.pointListSize());
    for (size_t i = 0; i < mesher.pointListSize(); ++i)
      points.emplace_back(source->transform().worldToIndex(mesher.pointList()[i]));
    std::vector<openvdb::Vec4I> polygons;
    for (size_t i = 0; i < mesher.polygonPoolListSize(); ++i) {
      const auto &pool = mesher.polygonPoolList()[i];
      for (size_t j = 0; j < pool.numQuads(); ++j)
        polygons.push_back(pool.quad(j));
      for (size_t j = 0; j < pool.numTriangles(); ++j) {
        const auto &t = pool.triangle(j);
        polygons.emplace_back(t[0], t[1], t[2], openvdb::util::INVALID_IDX);
      }
    }
    if (polygons.size() > 2000000)
      throw std::runtime_error("Triangle budget exceeded");
    openvdb::tools::QuadAndTriangleDataAdapter<openvdb::Vec3s, openvdb::Vec4I> mesh(points,
                                                                                    polygons);
    // Preserve every isosurface: native unsigned distances avoid inside/outside
    // classification discarding nested cavity surfaces. Transfer only the original sign.
    auto result = openvdb::tools::meshToVolume<openvdb::FloatGrid>(
        mesh, source->transform(), width, width,
        openvdb::tools::UNSIGNED_DISTANCE_FIELD | openvdb::tools::DISABLE_RENORMALIZATION);
    auto signs = source->getConstAccessor();
    for (auto value = result->beginValueAll(); value; ++value)
      value.setValue(std::copysign(std::abs(*value), signs.getValue(value.getCoord())));
    result->setGridClass(openvdb::GRID_LEVEL_SET);
    if (result->activeVoxelCount() > 1000000)
      throw std::runtime_error("Voxel budget exceeded");
    result->setName("distance");
    openvdb::io::File output(argv[2]);
    output.write(openvdb::GridPtrVec{result});
    output.close();
    return 0;
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 2;
  }
}
