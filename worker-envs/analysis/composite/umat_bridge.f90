! Native ABI adapter only. The published UMAT supplies all constitutive/damage algorithms.
! CalculiX's Abaqus interface does not initialize CELENT: supply Gmsh element-volume lengths.
subroutine umat(stress,statev,ddsdde,sse,spd,scd,rpl,ddsddt,drplde,drpldt,stran,dstran, &
                time,dtime,temp,dtemp,predef,dpred,cmname,ndi,nshr,ntens,nstatv,props, &
                nprops,coords,drot,pnewdt,celent,dfgrd0,dfgrd1,noel,npt,layer,kspt,kstep,kinc)
  implicit none
  character(len=80) :: cmname
  integer :: ndi,nshr,ntens,nstatv,nprops,noel,npt,layer,kspt,kstep,kinc
  double precision :: stress(ntens),statev(nstatv),ddsdde(ntens,ntens),sse,spd,scd,rpl
  double precision :: ddsddt(ntens),drplde(ntens),drpldt,stran(ntens),dstran(ntens)
  double precision :: time(2),dtime,temp,dtemp,predef(1),dpred(1),props(nprops),coords(3)
  double precision :: drot(3,3),pnewdt,celent,dfgrd0(3,3),dfgrd1(3,3),length
  double precision, allocatable, save :: lengths(:)
  integer :: unit_id,io_status,count,i
  if (.not.allocated(lengths)) then
    open(newunit=unit_id,file='characteristic_lengths.dat',status='old',action='read',iostat=io_status)
    if (io_status /= 0) error stop 'Missing native element lengths for Hashin material'
    read(unit_id,*,iostat=io_status) count
    if (io_status /= 0 .or. count < 1) error stop 'Invalid element-length header'
    allocate(lengths(count))
    do i=1,count
      read(unit_id,*,iostat=io_status) lengths(i)
      if (io_status /= 0 .or. lengths(i) <= 0) error stop 'Invalid native element length'
    end do
    close(unit_id)
  end if
  if (noel < 1 .or. noel > size(lengths)) error stop 'Material element identity mismatch'
  if (nprops /= 35 .or. nstatv /= 51) error stop 'Invalid published Hashin material layout'
  length=lengths(noel)
  call hashin_umat(stress,statev,ddsdde,sse,spd,scd,rpl,ddsddt,drplde,drpldt,stran,dstran, &
                  time,dtime,temp,dtemp,predef,dpred,cmname,ndi,nshr,ntens,nstatv,props, &
                  nprops,coords,drot,pnewdt,length,dfgrd0,dfgrd1,noel,npt,layer,kspt,kstep,kinc)
end subroutine umat
