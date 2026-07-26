package cn.iocoder.yudao.module.mdm.dal.mysql.tank;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.TankPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.tank.TankDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface TankMapper extends BaseMapperX<TankDO> {

    default PageResult<TankDO> selectPage(TankPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<TankDO>()
                .likeIfPresent(TankDO::getTankCode, reqVO.getTankCode())
                .eqIfPresent(TankDO::getStationCode, reqVO.getStationCode())
                .eqIfPresent(TankDO::getOilCode, reqVO.getOilCode())
                .eqIfPresent(TankDO::getStatus, reqVO.getStatus())
                .orderByDesc(TankDO::getId));
    }

    default TankDO selectByTankCode(String tankCode) {
        return selectOne(TankDO::getTankCode, tankCode);
    }

}
